// Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
// The residents' web portal (v1.6, WEB-01 to 06): one page for a phone's browser, English and Urdu. It calls the resident API
// exactly as the app does, so every rule is the server's: a resident sees only their own houses, and nothing here changes a bill.
(function () {
	"use strict";
	const API = "/api/method/utility_billing.api.resident_v1.";
	const KEY = "ums_portal_v1";
	const app = document.getElementById("app");
	const nav = document.getElementById("nav");
	let view = "home";
	let poll = null;

	// ------------------------------------------------------------ words
	const UR = {
		"Residents' Portal": "رہائشی پورٹل", "Sign in": "سائن اِن", "Sign in with your bill": "اپنے بل سے سائن اِن کریں",
		"Reference number (on your bill)": "حوالہ نمبر (بل پر درج)", "App code (on your bill)": "ایپ کوڈ (بل پر درج)", "Your name": "آپ کا نام",
		"Mobile number": "موبائل نمبر", "PIN (4 to 6 digits)": "پِن (4 سے 6 ہندسے)", "I agree that the society keeps my name and mobile number for this portal.":
			"میں متفق ہوں کہ سوسائٹی اس پورٹل کے لیے میرا نام اور موبائل نمبر محفوظ رکھے۔",
		"I don't have my bill": "میرے پاس بل نہیں ہے", "I have my bill": "میرے پاس بل ہے", "Ask the office to approve": "دفتر سے منظوری مانگیں",
		"Last 4 digits of the account holder's CNIC": "کھاتہ دار کے شناختی کارڈ کے آخری 4 ہندسے", "The office checks your request and approves it.": "دفتر آپ کی درخواست دیکھ کر منظور کرتا ہے۔",
		"Choose a PIN (4 to 6 digits)": "پِن منتخب کریں (4 سے 6 ہندسے)",
		"New here? Choose a PIN you'll remember. Already use the app? Enter its mobile number and PIN.": "پہلی بار؟ ایسا پِن منتخب کریں جو آپ کو یاد رہے۔ ایپ استعمال کرتے ہیں؟ اس کا موبائل نمبر اور پِن درج کریں۔",
		"Home": "ہوم", "Bills": "بل", "Services": "خدمات", "Notices": "اطلاعات", "More": "مزید", "House": "گھر", "Waiting for the office": "دفتر کی منظوری کا انتظار",
		"Not approved": "منظور نہیں ہوا", "Paid": "ادا شدہ", "Due": "واجب الادا", "Payable today": "آج قابلِ ادائیگی", "Due date": "آخری تاریخ",
		"After the due date": "آخری تاریخ کے بعد", "Reference": "حوالہ", "Pay online": "آن لائن ادائیگی", "How to pay": "ادائیگی کا طریقہ", "View bill": "بل دیکھیں",
		"No bill yet.": "ابھی کوئی بل نہیں۔", "Last payment": "آخری ادائیگی", "Bills of the last 12 months": "پچھلے 12 ماہ کے بل", "Receipts": "رسیدیں",
		"Open PDF": "پی ڈی ایف کھولیں", "Nothing here yet.": "ابھی یہاں کچھ نہیں۔", "Back": "واپس", "Amount": "رقم", "Convenience fee": "سہولت فیس", "Total": "کل",
		"Choose how to pay": "ادائیگی کا طریقہ چنیں", "Card": "کارڈ", "Continue to payment": "ادائیگی کی طرف بڑھیں", "Payment in process. Finish it on the payment page; this page updates by itself.":
			"ادائیگی جاری ہے۔ ادائیگی کے صفحے پر مکمل کریں؛ یہ صفحہ خود تازہ ہو جائے گا۔",
		"Payment received. Thank you.": "ادائیگی موصول ہو گئی۔ شکریہ۔", "Online payment isn't offered by your society. Use the ways below.": "آپ کی سوسائٹی آن لائن ادائیگی پیش نہیں کرتی۔ نیچے دیے گئے طریقے استعمال کریں۔",
		"Scan to pay": "ادائیگی کے لیے اسکین کریں", "Nothing is due on this bill.": "اس بل پر کچھ واجب الادا نہیں۔", "Test payment": "آزمائشی ادائیگی", "Another amount": "دوسری رقم",
		"Complaints": "شکایات", "Requests": "درخواستیں", "Facility booking": "سہولت کی بکنگ", "Gate passes": "گیٹ پاس", "Bill assistant": "بل معاون",
		"New complaint": "نئی شکایت", "What is the problem?": "مسئلہ کیا ہے؟", "Details": "تفصیل", "Photo (optional)": "تصویر (اختیاری)", "Send": "بھیجیں",
		"It is fixed": "ٹھیک ہو گیا", "Not fixed": "ٹھیک نہیں ہوا", "Rating (1 to 5)": "درجہ (1 سے 5)", "Expected by": "متوقع وقت", "New request": "نئی درخواست",
		"Service": "خدمت", "Account": "کھاتہ", "Documents": "دستاویزات", "The office asks": "دفتر کا سوال", "Your answer": "آپ کا جواب", "Outage": "تعطل",
		"Mark all as read": "سب پڑھا ہوا", "Facilities": "سہولیات", "My bookings": "میری بکنگ", "Date": "تاریخ", "Choose slots in a row": "لگاتار اوقات چنیں",
		"Guests": "مہمان", "Purpose": "مقصد", "Book": "بک کریں", "Fee": "فیس", "Refundable deposit": "قابلِ واپسی زرِ ضمانت", "The office approves each booking.": "ہر بکنگ دفتر منظور کرتا ہے۔",
		"Cancel booking": "بکنگ منسوخ کریں", "Cancel this booking?": "یہ بکنگ منسوخ کریں؟", "New pass": "نیا پاس", "Visitor": "مہمان", "Delivery": "ڈیلیوری",
		"Service worker": "ملازم / کاریگر", "Visitor's name": "مہمان کا نام", "Vehicle number": "گاڑی نمبر", "Valid until": "کب تک کارآمد", "Comes regularly": "باقاعدہ آتا ہے",
		"Days": "دن", "Make the pass": "پاس بنائیں", "Pass code": "پاس کوڈ", "Show this code or QR at the gate.": "یہ کوڈ یا کیو آر گیٹ پر دکھائیں۔", "Cancel pass": "پاس منسوخ کریں",
		"At the gate now": "ابھی گیٹ پر", "Let in": "اندر آنے دیں", "Refuse": "انکار", "Who came": "کون آیا", "Ask about your bills": "اپنے بلوں کے بارے میں پوچھیں",
		"Type your question": "اپنا سوال لکھیں", "Ask": "پوچھیں", "questions left today": "آج کے باقی سوال", "The assistant answers only from your own bills. For a correction, ask the office.":
			"معاون صرف آپ کے اپنے بلوں سے جواب دیتا ہے۔ درستی کے لیے دفتر سے رابطہ کریں۔",
		"Profile": "پروفائل", "Language": "زبان", "Save": "محفوظ کریں", "Sign out": "سائن آؤٹ", "Office": "دفتر", "Add another house": "ایک اور گھر شامل کریں",
		"Something went wrong. Try again.": "کچھ غلط ہو گیا۔ دوبارہ کوشش کریں۔", "Loading": "لوڈ ہو رہا ہے", "Saved.": "محفوظ ہو گیا۔", "Sent.": "بھیج دیا گیا۔",
		"Phone": "فون", "Status": "حالت", "From": "سے", "To": "تک", "Free": "خالی", "In": "اندر", "Out": "باہر", "Emergency": "ایمرجنسی", "Requested": "درخواست دی گئی",
		"Approved": "منظور", "Refused": "نامنظور", "Cancelled": "منسوخ", "Done": "مکمل", "Active": "فعال", "Used": "استعمال شدہ", "Expired": "ختم", "Linked": "منسلک",
		"Pending": "زیرِ غور", "Add": "شامل کریں", "Close": "بند کریں", "Open": "کھولیں", "Powered by": "تیار کردہ", "Paid by": "ذریعہ ادائیگی",
		"Mon": "پیر", "Tue": "منگل", "Wed": "بدھ", "Thu": "جمعرات", "Fri": "جمعہ", "Sat": "ہفتہ", "Sun": "اتوار",
		// v1.7: full payment only, installments on request
		"Installments": "اقساط",
		"Arrears": "بقایاجات",
		"Ask to pay in installments": "اقساط میں ادائیگی کی درخواست کریں",
		"Let the office decide": "دفتر طے کرے",
		"Months": "مہینے",
		"Note for the office": "دفتر کے لیے نوٹ",
		"Part payments aren't accepted. You can ask to pay the arrears in monthly installments; the current bill is paid in full.": "جزوی ادائیگی قبول نہیں کی جاتی۔ آپ بقایاجات ماہانہ اقساط میں ادا کرنے کی درخواست کر سکتے ہیں؛ موجودہ بل پورا ادا کیا جاتا ہے۔",
		"Part payments aren't accepted. If you can't pay in full, ask for installments under Bills.": "جزوی ادائیگی قبول نہیں کی جاتی۔ اگر آپ پوری رقم ادا نہیں کر سکتے تو بل کے صفحے پر اقساط کی درخواست کریں۔",
		"You have asked to pay in installments. The office will answer.": "آپ نے اقساط میں ادائیگی کی درخواست کی ہے۔ دفتر جواب دے گا۔",
		"Pay now": "ابھی ادا کریں",
		"Down payment of the installment plan": "اقساط کے منصوبے کی پیشگی رقم",
		"Under your installment plan. The rest of the arrears isn't due yet.": "آپ کے اقساط کے منصوبے کے مطابق۔ باقی بقایاجات ابھی واجب الادا نہیں۔",
		"Payable now. It differs from the bill because of charges or payments since the bill was made.": "ابھی قابلِ ادائیگی۔ بل بننے کے بعد کے واجبات یا ادائیگیوں کی وجہ سے یہ بل سے مختلف ہے۔",
		"Amount due": "واجب الادا رقم",
		// v1.7.4: a plan runs from approval; withdrawals
		"One installment is added to each coming bill.": "ہر آنے والے بل میں ایک قسط شامل کی جاتی ہے۔",
		"Still to come in installments": "اقساط میں باقی رقم",
		"Pay the remaining installments now": "باقی اقساط ابھی ادا کریں",
		"The installment plan ends and the remaining amount is added to your bill now. This can't be undone. Continue?": "اقساط کا منصوبہ ختم ہو جائے گا اور باقی رقم ابھی آپ کے بل میں شامل ہو جائے گی۔ یہ واپس نہیں ہو سکتا۔ جاری رکھیں؟",
		"Amount on hold": "روکی گئی رقم",
		"Not payable while it is on hold. You can add it to your bill to pay it now.": "جب تک یہ رقم روکی ہوئی ہے، قابلِ ادا نہیں۔ آپ اسے ابھی ادا کرنے کے لیے اپنے بل میں شامل کر سکتے ہیں۔",
		"Held by the society": "سوسائٹی کے فیصلے سے روکی گئی",
		"Held by court order": "عدالتی حکم سے روکی گئی",
		"This amount is added to your bill now. This can't be undone. Continue?": "یہ رقم ابھی آپ کے بل میں شامل ہو جائے گی۔ یہ واپس نہیں ہو سکتا۔ جاری رکھیں؟",
		"Add to my bill to pay now": "ابھی ادا کرنے کے لیے بل میں شامل کریں",
		"Withdrawn": "واپس لیا گیا", "Scheduled": "طے شدہ", "Billed": "بل میں شامل", "Missed": "ادا نہیں ہوئی",
		"What to pay": "کیا ادا کرنا ہے",
	};
	const t = (s) => (S.lang === "ur" && UR[s]) || s;
	const money = (n) => "Rs " + Number(n || 0).toLocaleString("en-PK", { maximumFractionDigits: 2 });
	const iso = (s) => (s ? "⁦" + s + "⁩" : "");  // keeps a date's order inside right-to-left text
	const day = (s) => iso(s ? String(s).slice(0, 10) : "");
	const when = (s) => iso(s ? String(s).slice(0, 16).replace("T", " ") : "");
	const uid = (p) => `${p}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`.toUpperCase();
	let S = load();

	function load() {
		let s = {};
		try { s = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { s = {}; }
		if (!s.device) s.device = uid("WEB");
		if (!s.lang) s.lang = "en";
		return s;
	}
	function save() { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) { /* private mode: the session lasts while the page is open */ } }

	// ------------------------------------------------------------ small tools
	function h(tag, attrs, ...kids) {
		const e = document.createElement(tag);
		for (const [k, v] of Object.entries(attrs || {})) {
			if (v === null || v === undefined || v === false) continue;
			if (k === "class") e.className = v;
			else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
			else if (k === "value") e.value = v;
			else e.setAttribute(k, v === true ? "" : v);
		}
		for (const kid of kids.flat(Infinity)) if (kid !== null && kid !== undefined && kid !== false) e.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
		return e;
	}
	const show = (...kids) => { app.replaceChildren(...kids.flat(Infinity).filter(Boolean)); window.scrollTo(0, 0); };
	const msg = (text, kind) => h("div", { class: "msg " + (kind || "") }, text);
	const row = (a, b) => h("div", { class: "row" }, h("span", { class: "soft" }, a), h("span", {}, b));
	const ltr = (s) => h("span", { class: "ltr" }, s);
	const tagOf = (status) => h("span", { class: "tag " + ({ Paid: "ok", Approved: "ok", Active: "ok", Linked: "ok", Allowed: "ok", Resolved: "ok", Closed: "ok", Done: "ok",
		Requested: "warn", Pending: "warn", Waiting: "warn", Started: "warn", Due: "warn", Refused: "bad", Failed: "bad", Cancelled: "", Expired: "" }[status] || "") }, t(status));
	const back = (to) => h("button", { class: "btn", type: "button", onclick: () => go(to) }, "‹ " + t("Back"));
	const field = (label, input) => [h("label", {}, t(label)), input];

	function serverText(j) {
		try {
			const list = JSON.parse(j._server_messages || "[]").map((m) => JSON.parse(m).message).filter(Boolean);
			if (list.length) return list.join(" ").replace(/<[^>]+>/g, "");
		} catch (e) { /* fall through */ }
		return j.message && typeof j.message === "string" ? j.message : "";
	}

	async function api(name, data) {
		const body = new URLSearchParams();
		for (const [k, v] of Object.entries(data || {})) if (v !== undefined && v !== null) body.append(k, typeof v === "object" ? JSON.stringify(v) : v);
		let r;
		try {
			// no cookies: the portal is its own sign-in (the token below), never a desk session that happens to be open in this browser
			r = await fetch(API + name, { method: "POST", body, credentials: "omit", headers: S.token ? { "X-Resident-Token": S.token } : {} });
		} catch (e) { throw new Error(t("Something went wrong. Try again.")); }
		const j = await r.json().catch(() => ({}));
		if (!r.ok) {
			if (j.exc_type === "PhoneRefused" && S.token) { S.token = null; save(); setTimeout(start, 0); }
			throw new Error(serverText(j) || t("Something went wrong. Try again."));
		}
		return j.message;
	}

	/** Run a step from a button: the button waits, an error shows above the form. */
	async function act(btn, box, fn) {
		const old = btn.textContent;
		btn.disabled = true; btn.textContent = "…";
		box && box.replaceChildren();
		try { await fn(); } catch (e) { box ? box.replaceChildren(msg(e.message, "bad")) : alert(e.message); } finally { btn.disabled = false; btn.textContent = old; }
	}

	function photoOf(input) {
		const f = input.files && input.files[0];
		if (!f) return Promise.resolve(null);
		return new Promise((resolve, reject) => {
			const img = new Image();
			img.onload = () => {
				const scale = Math.min(1, 1600 / Math.max(img.width, img.height));
				const c = document.createElement("canvas");
				c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
				c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
				resolve(c.toDataURL("image/jpeg", 0.82).split(",")[1]);
			};
			img.onerror = () => reject(new Error(t("Something went wrong. Try again.")));
			img.src = URL.createObjectURL(f);
		});
	}

	function openPdf(b64, name) {
		const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
		const url = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
		const a = h("a", { href: url, target: "_blank", download: name });
		document.body.append(a); a.click(); a.remove();
		setTimeout(() => URL.revokeObjectURL(url), 60000);
	}

	// ------------------------------------------------------------ the frame
	function setLang() {
		document.documentElement.lang = S.lang === "ur" ? "ur" : "en";
		document.body.dir = S.lang === "ur" ? "rtl" : "ltr";
		document.getElementById("lang").textContent = S.lang === "ur" ? "English" : "اردو";
	}
	document.getElementById("lang").addEventListener("click", () => {
		S.lang = S.lang === "ur" ? "en" : "ur"; save(); setLang();
		if (S.token) api("update_profile", { language: S.lang === "ur" ? "Urdu" : "English" }).catch(() => {});
		S.token ? go(view) : signIn();
	});

	const EMBLEM = "/assets/utility_billing/images/smart-ums-emblem.png", MAKER_LOGO = "/assets/utility_billing/images/softverx-logo.png";

	function brand(card) {
		if (!card) return;
		document.getElementById("society").textContent = card.name || t("Residents' Portal");
		// v1.6.1: the society's logo; without one (or one that can't load), the product's emblem, so the header is never bare
		const logo = document.getElementById("logo");
		logo.onerror = () => { if (logo.getAttribute("src") !== EMBLEM) logo.src = EMBLEM; else logo.hidden = true; };
		logo.src = card.logo || EMBLEM; logo.hidden = false;
		document.title = (card.name ? card.name + " · " : "") + t("Residents' Portal");
	}

	const TABS = [["home", "Home"], ["bills", "Bills"], ["services", "Services"], ["notices", "Notices"], ["more", "More"]];
	function drawNav() {
		nav.hidden = !S.token;
		nav.firstElementChild.replaceChildren(...TABS.map(([id, label]) => h("button", { type: "button", class: view === id || (VIEWS[view] || {}).tab === id ? "on" : "",
			onclick: () => go(id) }, t(label), id === "notices" && S.unread ? h("span", { class: "dot" }, S.unread) : null)));
	}

	const VIEWS = {};
	async function go(name, arg) {
		clearInterval(poll); poll = null;
		view = name;
		drawNav();
		show(h("div", { class: "spin" }, t("Loading") + "…"));
		try { await VIEWS[name].draw(arg); } catch (e) { show(msg(e.message, "bad"), h("button", { class: "btn", onclick: () => go("home") }, t("Home"))); }
		drawNav();
	}

	const house = () => (S.houses || []).find((x) => x.house === S.house && x.status === "Linked") || (S.houses || []).find((x) => x.status === "Linked");
	const houseName = (x) => [x.house_no, x.block].filter(Boolean).join(", ") || x.house;

	function housePicker() {
		const linked = (S.houses || []).filter((x) => x.status === "Linked");
		if (linked.length < 2) return null;
		return h("select", { onchange: (e) => { S.house = e.target.value; save(); go(view); } }, linked.map((x) => h("option", { value: x.house, selected: x.house === (house() || {}).house },
			`${t("House")} ${houseName(x)} · ${x.society_name}`)));
	}

	// ------------------------------------------------------------ sign-in (WEB-01)
	async function signIn(withBill = true, adding = false) {
		nav.hidden = true;
		const box = h("div");
		const f = {
			ref: h("input", { inputmode: "numeric", autocomplete: "off", maxlength: 20 }), code: h("input", { autocomplete: "off", maxlength: 9, placeholder: "ABCD-2345", style: "text-transform:uppercase" }),
			name: h("input", { autocomplete: "off", maxlength: 80 }), mobile: h("input", { inputmode: "tel", autocomplete: "tel", maxlength: 15, placeholder: "03001234567" }),
			pin: h("input", { type: "password", inputmode: "numeric", autocomplete: "off", maxlength: 6 }), cnic: h("input", { inputmode: "numeric", maxlength: 4 }),
			agree: h("input", { type: "checkbox" }),
		};
		const send = h("button", { class: "btn main wide", type: "submit" }, t(withBill ? "Sign in" : "Ask the office to approve"));
		const form = h("form", { class: "card", onsubmit: (e) => {
			e.preventDefault();
			act(send, box, async () => {
				const common = { reference_no: f.ref.value.trim(), device_id: S.device, device_name: "Web portal", platform: "web" };
				const who = adding ? { resident_token: S.token } : { full_name: f.name.value.trim(), mobile_no: f.mobile.value.trim(), pin: f.pin.value, agreed: f.agree.checked ? 1 : 0 };
				const out = withBill ? await api("link_with_code", { ...common, ...who, house_code: f.code.value.trim().toUpperCase() })
					: await api("ask_desk", { ...common, ...who, cnic_last4: f.cnic.value.trim() });
				if (out.token) S.token = out.token;
				S.houses = out.houses; save();
				start();
			});
		} },
			field("Reference number (on your bill)", f.ref),
			withBill ? field("App code (on your bill)", f.code) : field("Last 4 digits of the account holder's CNIC", f.cnic),
			adding ? null : [field("Your name", f.name), field("Mobile number", f.mobile), field("Choose a PIN (4 to 6 digits)", f.pin),
				h("p", { class: "soft" }, t("New here? Choose a PIN you'll remember. Already use the app? Enter its mobile number and PIN.")),
				h("label", { class: "check" }, f.agree, h("span", {}, t("I agree that the society keeps my name and mobile number for this portal.")))],
			withBill ? null : h("p", { class: "soft" }, t("The office checks your request and approves it.")), send);
		show(h("h1", {}, t(adding ? "Add another house" : withBill ? "Sign in with your bill" : "Sign in")), box, form,
			h("div", { class: "btns" }, h("button", { class: "btn", type: "button", onclick: () => signIn(!withBill, adding) }, t(withBill ? "I don't have my bill" : "I have my bill")),
				adding ? back("more") : null), foot());
	}

	// v1.6.1: the maker's logo, as on the sign-in page; its name stays as the picture's text
	const foot = () => h("div", { class: "foot" }, h("span", {}, t("Powered by")), h("img", { src: MAKER_LOGO, alt: "SoftVerx" }),
		h("span", { class: "ltr" }, `· ${window.UMS_PORTAL.product} ${window.UMS_PORTAL.version}`));

	// ------------------------------------------------------------ home (WEB-02, 05)
	VIEWS.home = { async draw() {
		const hs = await api("houses"); S.houses = hs.houses; save();
		const mine = house();
		const waiting = (S.houses || []).filter((x) => x.status !== "Linked");
		const out = [housePicker()];
		for (const w of waiting) out.push(msg(`${t("House")} ${houseName(w)}: ${t(w.status === "Pending" ? "Waiting for the office" : "Not approved")}${w.reason ? " (" + w.reason + ")" : ""}`, w.status === "Pending" ? "warn" : "bad"));
		if (!mine) return show(out, h("button", { class: "btn", onclick: () => signIn(true, true) }, t("Add another house")), signOutButton());
		S.house = mine.house; save();
		const [home, info, ask] = await Promise.all([api("home", { house: mine.house }), api("contacts", { society: mine.society }).catch(() => null), api("gate_questions").catch(() => ({ questions: [] }))]);
		brand(info);
		if (home.outage) out.push(msg(`${t("Outage")}: ${home.outage.cause || home.outage.utility || ""} ${home.outage.expected ? "· " + when(home.outage.expected) : ""}`, "warn"));
		for (const q of ask.questions) out.push(gateQuestion(q));
		out.push(h("h1", {}, `${t("House")} ${houseName(mine)}`));
		for (const a of home.accounts) {
			const b = a.bill;
			out.push(h("div", { class: "card" },
				h("div", { class: "row" }, h("strong", {}, a.utility), b ? tagOf(b.paid ? "Paid" : "Due") : null),
				b ? [h("div", { class: "big" }, money(b.paid ? 0 : b.payable_today)),
					a.due_now && a.due_now.why === "plan" ? h("p", { class: "soft" }, t("Under your installment plan. The rest of the arrears isn't due yet.")) : null,
					a.due_now && a.due_now.why === "changed" ? h("p", { class: "soft" }, t("Payable now. It differs from the bill because of charges or payments since the bill was made.")) : null,
					row(t("Due date"), day(b.due_date)), row(t("After the due date"), money(b.payable_after_due_date)),
					row(t("Reference"), ltr(a.reference_no)), a.last_payment ? row(t("Last payment"), `${money(a.last_payment.amount)} · ${day(a.last_payment.date)}`) : null,
					h("div", { class: "btns" }, b.paid ? null : h("button", { class: "btn main", onclick: () => go("pay", { bill: b.id }) }, t("Pay online")),
						h("button", { class: "btn", onclick: (e) => act(e.target, null, async () => { const p = await api("bill_pdf", { bill: b.id }); openPdf(p.content_b64, p.file_name); }) }, t("View bill")))]
					: h("p", { class: "soft" }, t("No bill yet."))));
		}
		if (home.accounts.length > 1 && home.combined && home.combined.bill) out.push(h("div", { class: "card" }, h("strong", {}, t("Total")), h("div", { class: "big" }, money(home.combined.bill.payable_today || 0)),
			home.combined.bill.payable_today > 0 ? h("div", { class: "btns" }, h("button", { class: "btn main", onclick: () => go("pay", { bill: home.combined.bill.id }) }, t("Pay online"))) : null));
		show(out, foot());
		api("notices").then((n) => { S.unread = n.unread; drawNav(); }).catch(() => {});
	} };

	function gateQuestion(q) {
		const box = h("div", { class: "card" });
		const answer = (allow) => (e) => act(e.target, null, async () => { const r = await api("gate_answer", { question: q.id, allow }); box.replaceChildren(msg(`${q.name}: ${t(r.status)}`, r.status === "Allowed" ? "ok" : "warn")); });
		box.append(h("strong", {}, t("At the gate now")), h("p", {}, `${t(q.kind)}: ${q.name}${q.vehicle ? " · " + q.vehicle : ""}`),
			h("div", { class: "btns" }, h("button", { class: "btn main", onclick: answer(1) }, t("Let in")), h("button", { class: "btn", onclick: answer(0) }, t("Refuse"))));
		return box;
	}

	// ------------------------------------------------------------ bills and receipts (WEB-02)
	VIEWS.bills = { async draw() {
		const mine = house();
		if (!mine) return go("home");
		const [home, inst] = await Promise.all([api("home", { house: mine.house }), api("installments", { house: mine.house }).catch(() => ({ accounts: [] }))]);
		const out = [housePicker(), h("h1", {}, t("Bills"))];
		for (const a of home.accounts) {
			const [b, r] = await Promise.all([api("bills", { account: a.account }), api("receipts", { account: a.account })]);
			out.push(h("h2", {}, `${a.utility} · `, ltr(a.reference_no)));
			const plan = planCard(inst.accounts.find((p) => p.account === a.account), mine, a);
			if (plan) out.push(plan);
			const onHold = heldCard(inst.accounts.find((p) => p.account === a.account), mine);
			if (onHold) out.push(onHold);
			out.push(h("p", { class: "soft" }, t("Bills of the last 12 months")));
			if (!b.bills.length) out.push(h("p", { class: "soft" }, t("Nothing here yet.")));
			for (const x of b.bills) out.push(h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, String(x.month).slice(0, 7)), h("span", {}, money(x.payable_by_due_date))),
				row(t("Due date"), day(x.due_date)), h("div", { class: "btns" },
					h("button", { class: "btn", onclick: (e) => act(e.target, null, async () => { const p = await api("bill_pdf", { bill: x.id }); openPdf(p.content_b64, p.file_name); }) }, t("Open PDF")),
					h("button", { class: "btn", onclick: () => go("pay", { bill: x.id }) }, t("How to pay")))));
			out.push(h("p", { class: "soft" }, t("Receipts")));
			if (!r.receipts.length) out.push(h("p", { class: "soft" }, t("Nothing here yet.")));
			for (const x of r.receipts) out.push(h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, day(x.date)), h("span", {}, money(x.amount))), row(t("Paid by"), x.channel),
				h("div", { class: "btns" }, h("button", { class: "btn", onclick: (e) => act(e.target, null, async () => { const p = await api("receipt_pdf", { receipt: x.id }); openPdf(p.content_b64, p.file_name); }) }, t("Open PDF")))));
		}
		show(out);
	}, tab: "bills" };

	// v1.7: installments. Part payments aren't taken; a resident who can't pay the arrears in full asks here, and the office
	// answers with a plan (its down payment, then one installment on each bill).
	function planCard(p, mine, a) {
		if (!p) return null;
		const box = h("div", { class: "card" }, h("strong", {}, t("Installments")));
		const add = (...kids) => box.append(...kids.flat(3).filter(Boolean));  // a field is a pair of elements; a missing part is null
		if (p.plan) {
			// v1.7.4: a plan runs from its approval; the resident may end it and pay the rest now
			add(h("p", {}, `${p.plan.installments} × ${money(p.plan.installment_amount)}`), h("p", { class: "soft" }, t("One installment is added to each coming bill.")));
			for (const s of p.plan.schedule) add(row(`${s.number}. ${String(s.month).slice(0, 7)}`, `${money(s.amount)} · ${t(s.status)}`));
			if (p.plan.can_withdraw) {
				const id = uid("WEBW");
				add(row(t("Still to come in installments"), money(p.plan.deferred)),
					h("button", { class: "btn wide", type: "button", onclick: (e) => {
						if (!window.confirm(t("The installment plan ends and the remaining amount is added to your bill now. This can't be undone. Continue?"))) return;
						act(e.target, box, async () => {
							await api("plan_withdraw", { house: mine.house, account: p.account, app_id: id, source: "Portal" });
							go("bills");
						});
					} }, t("Pay the remaining installments now")));
			}
		} else if (p.request && p.request.status === "Open") {
			add(h("p", { class: "soft" }, t("You have asked to pay in installments. The office will answer.")));
		} else if (p.can_ask) {
			if (p.request && p.request.status === "Declined" && p.request.reply) add(msg(p.request.reply, "warn"));
			const months = h("select", {}, h("option", { value: "" }, t("Let the office decide")), [2, 3, 4, 6, 9, 12].map((n) => h("option", { value: n }, String(n))));
			const note = h("textarea", { maxlength: 500 });
			const id = uid("WEBI");
			add(row(t("Arrears"), money(p.owed_arrears)), h("p", { class: "soft" }, t("Part payments aren't accepted. You can ask to pay the arrears in monthly installments; the current bill is paid in full.")),
				field("Months", months), field("Note for the office", note),
				h("button", { class: "btn main wide", type: "button", onclick: (e) => act(e.target, box, async () => {
					await api("installment_request", { house: mine.house, account: p.account, months: months.value || undefined, note: note.value, app_id: id, source: "Portal" });
					go("bills");
				}) }, t("Ask to pay in installments")));
		} else return null;
		return box;
	}

	// v1.7.4: amounts on hold (by court order or by the society). The resident may add one to the bill to pay it now.
	function heldCard(p, mine) {
		if (!p || !(p.held || []).length) return null;
		const box = h("div", { class: "card" }, h("strong", {}, t("Amount on hold")));
		box.append(h("p", { class: "soft" }, t("Not payable while it is on hold. You can add it to your bill to pay it now.")));
		for (const x of p.held) {
			const id = uid("WEBH");
			box.append(...[row(x.placed_by === "Society decision" ? t("Held by the society") : t("Held by court order"), money(x.amount))].flat(3).filter(Boolean),
				h("button", { class: "btn wide", type: "button", onclick: (e) => {
					if (!window.confirm(t("This amount is added to your bill now. This can't be undone. Continue?"))) return;
					act(e.target, box, async () => {
						await api("held_withdraw", { house: mine.house, account: p.account, held: x.id, app_id: id, source: "Portal" });
						go("bills");
					});
				} }, t("Add to my bill to pay now")));
		}
		return box;
	}

	// ------------------------------------------------------------ paying (WEB-05)
	VIEWS.pay = { tab: "bills", async draw({ bill }) {
		const [o, info] = await Promise.all([api("pay_options", { bill }), api("pay_info", { bill })]);
		const box = h("div");
		const out = [back("bills"), h("h1", {}, t("How to pay")), box, h("div", { class: "card" }, row(t("Reference"), ltr(info.reference_no)), row(t("Payable today"), money(o.amount_due === 0 ? 0 : info.amount_today)),
			row(t("Due date"), day(info.due_date)))];
		if (o.on && o.methods.length && o.amount_due > 0) {
			let chosen = o.methods[0];
			const sum = h("div");
			// v1.7: only the amount due is taken; the one other amount is the down payment of an installment plan that waits for it
			let base = o.amount_due;
			const what = o.down_payment > 0 ? h("select", { onchange: (e) => { base = e.target.selectedIndex ? o.down_payment : o.amount_due; drawSum(); } },
				h("option", {}, `${t("Amount due")} · ${money(o.amount_due)}`), h("option", {}, `${t("Down payment of the installment plan")} · ${money(o.down_payment)}`)) : null;
			const drawSum = () => {
				sum.replaceChildren(row(t("Amount"), money(base)), chosen.fee_added && base === o.amount_due ? row(t("Convenience fee"), money(chosen.fee)) : null,
					chosen.fee_added && base === o.amount_due ? row(t("Total"), money(base + chosen.fee)) : null, chosen.test ? h("p", { class: "soft" }, t("Test payment")) : null,
					h("p", { class: "soft" }, t("Part payments aren't accepted. If you can't pay in full, ask for installments under Bills.")));
			};
			const pick = h("select", { onchange: (e) => { chosen = o.methods[e.target.selectedIndex]; drawSum(); } }, o.methods.map((m) => h("option", {}, t(m.method))));
			drawSum();
			const btn = h("button", { class: "btn main wide", type: "button", onclick: () => {
				const win = window.open("", "_blank");  // opened on the click itself, or the browser blocks it
				act(btn, box, async () => {
					let s;
					try { s = await api("pay_start", { bill, method: chosen.method, source: "Portal", amount: base === o.amount_due ? undefined : base }); } catch (e) { win && win.close(); throw e; }
					// v1.6.1: one address for every provider. For a provider that takes a form it is this site's relay page, which shows
					// the society and sends the form. (Before, a blocked new tab sent a form provider a plain address, which it refuses.)
					(win || window).location = s.open_url || s.url;
					watch(s.payment, box);
				});
			} }, t("Continue to payment"));
			out.push(h("div", { class: "card" }, h("strong", {}, t("Pay online")), field("Choose how to pay", pick), what ? field("What to pay", what) : null, sum, btn));
		} else out.push(msg(t(o.amount_due > 0 ? "Online payment isn't offered by your society. Use the ways below." : "Nothing is due on this bill."), o.amount_due > 0 ? "" : "ok"));
		const qr = await api("pay_qr", { bill }).catch(() => null);
		if (qr && qr.image) out.push(h("div", { class: "card" }, h("strong", {}, t("Scan to pay")), h("img", { class: "qr", src: qr.image, alt: "QR" })));
		for (const c of info.channels || []) out.push(h("div", { class: "card" }, h("strong", {}, c.bank || c.channel || ""), c.title ? row(t("Account"), c.title) : null,
			c.account ? row("", ltr(c.account)) : null, c.biller_code ? row(c.channel || "", ltr(c.biller_code)) : null));
		if (info.instructions) out.push(h("p", { class: "soft" }, info.instructions));
		show(out);
	} };

	function watch(payment, box) {
		box.replaceChildren(msg(t("Payment in process. Finish it on the payment page; this page updates by itself."), "warn"));
		clearInterval(poll);
		poll = setInterval(async () => {
			const s = await api("pay_status", { payment }).catch(() => null);
			if (!s || s.in_process) return;
			clearInterval(poll); poll = null;
			box.replaceChildren(msg(s.paid ? (s.message || t("Payment received. Thank you.")) : (s.message || t(s.status)), s.paid ? "ok" : "bad"));
		}, 3000);
	}

	// ------------------------------------------------------------ services (WEB-03, 04)
	VIEWS.services = { async draw() {
		const mine = house();
		if (!mine) return go("home");
		const [fac, gate, bot] = await Promise.all([api("facilities", { house: mine.house }).catch(() => ({ on: false })), api("gate_passes", { house: mine.house }).catch(() => ({ on: false })),
			api("bill_assistant", { house: mine.house }).catch(() => ({ on: false }))]);
		const item = (label, to, on = true) => (on ? h("button", { class: "btn wide", onclick: () => go(to) }, t(label)) : null);
		show(housePicker(), h("h1", {}, t("Services")), item("Complaints", "complaints"), item("Requests", "requests"), item("Facility booking", "bookings", fac.on),
			item("Gate passes", "gate", gate.on), item("Bill assistant", "assistant", bot.on));
	} };

	VIEWS.complaints = { tab: "services", async draw() {
		const mine = house();
		const [list, types] = await Promise.all([api("complaints"), api("complaint_types", { house: mine.house })]);
		const box = h("div");
		const type = h("select", {}, types.departments.map((d) => h("optgroup", { label: (S.lang === "ur" && d.name_ur) || d.name }, d.types.map((x) => h("option", { value: x.id }, (S.lang === "ur" && x.name_ur) || x.name)))));
		const note = h("textarea", { maxlength: 2000 });
		const photo = h("input", { type: "file", accept: "image/*" });
		const send = h("button", { class: "btn main wide", type: "submit" }, t("Send"));
		const id = uid("WEBC");
		const form = h("form", { class: "card", onsubmit: (e) => { e.preventDefault(); act(send, box, async () => {
			await api("new_complaint", { house: mine.house, complaint_type: type.value, note: note.value, photo_b64: await photoOf(photo), app_id: id });
			go("complaints");
		}); } }, h("strong", {}, t("New complaint")), field("What is the problem?", type), field("Details", note), field("Photo (optional)", photo), send);
		show(back("services"), h("h1", {}, t("Complaints")), box, form, h("div", { class: "list" }, list.complaints.map((c) => h("div", { class: "card", onclick: () => go("complaint", c.id) },
			h("div", { class: "row" }, h("strong", {}, c.type), tagOf(c.status)), h("div", { class: "soft" }, `${c.id} · ${when(c.registered_on)}`)))),
			list.complaints.length ? null : h("p", { class: "soft" }, t("Nothing here yet.")));
	} };

	VIEWS.complaint = { tab: "services", async draw(name) {
		const c = await api("complaint", { name });
		const box = h("div");
		const rating = h("select", {}, [5, 4, 3, 2, 1].map((n) => h("option", {}, n)));
		const why = h("textarea", {});
		show(back("complaints"), h("h1", {}, c.type), box, h("div", { class: "card" }, h("div", { class: "row" }, h("span", {}, c.id), tagOf(c.status)), row(t("Expected by"), when(c.expected_by)),
			c.where ? row(t("House"), c.where) : null),
			c.can_confirm ? h("div", { class: "card" }, field("Rating (1 to 5)", rating), h("div", { class: "btns" },
				h("button", { class: "btn main", onclick: (e) => act(e.target, box, async () => { await api("confirm", { name, rating: rating.value }); go("complaint", name); }) }, t("It is fixed")))) : null,
			c.can_reopen ? h("div", { class: "card" }, field("Details", why), h("div", { class: "btns" },
				h("button", { class: "btn", onclick: (e) => act(e.target, box, async () => { await api("not_fixed", { name, reason: why.value }); go("complaint", name); }) }, t("Not fixed")))) : null,
			c.history.map((x) => h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, x.action), h("span", { class: "soft" }, when(x.at))), x.note ? h("div", {}, x.note) : null)));
	} };

	VIEWS.requests = { tab: "services", async draw() {
		const mine = house();
		const [list, sv, home] = await Promise.all([api("requests"), api("services", { house: mine.house }), api("home", { house: mine.house })]);
		const box = h("div");
		const type = h("select", {}, sv.services.map((x) => h("option", { value: x.id }, x.name)));
		const account = h("select", {}, home.accounts.map((a) => h("option", { value: a.account }, `${a.utility} · ${a.reference_no}`)));
		const note = h("textarea", { maxlength: 2000 });
		const docs = h("div");
		const drawDocs = () => {
			const s = sv.services.find((x) => x.id === type.value) || { documents: [] };
			docs.replaceChildren(s.about ? h("p", { class: "soft" }, s.about) : "", ...s.documents.flatMap((d) => [h("label", {}, d.name + (d.required ? " *" : "")), h("input", { type: "file", accept: "image/*", "data-doc": d.name })]));
		};
		type.addEventListener("change", drawDocs); drawDocs();
		const send = h("button", { class: "btn main wide", type: "submit" }, t("Send"));
		const id = uid("WEBR");
		const form = sv.services.length ? h("form", { class: "card", onsubmit: (e) => { e.preventDefault(); act(send, box, async () => {
			const documents = [];
			for (const i of docs.querySelectorAll("input[type=file]")) { const p = await photoOf(i); if (p) documents.push({ name: i.dataset.doc, photo_b64: p }); }
			await api("new_request", { house: mine.house, request_type: type.value, account: account.value, note: note.value, documents, app_id: id });
			go("requests");
		}); } }, h("strong", {}, t("New request")), field("Service", type), field("Account", account), field("Details", note), docs, send) : null;
		show(back("services"), h("h1", {}, t("Requests")), box, form, h("div", { class: "list" }, list.requests.map((r) => h("div", { class: "card", onclick: () => go("request", r.id) },
			h("div", { class: "row" }, h("strong", {}, r.type), tagOf(r.status)), h("div", { class: "soft" }, `${r.id} · ${day(r.requested_on)}`)))),
			list.requests.length ? null : h("p", { class: "soft" }, t("Nothing here yet.")));
	} };

	VIEWS.request = { tab: "services", async draw(name) {
		const r = await api("request", { name });
		const box = h("div");
		const out = [back("requests"), h("h1", {}, r.type), box, h("div", { class: "card" }, h("div", { class: "row" }, h("span", {}, r.id), tagOf(r.status)), r.result ? h("p", {}, r.result) : null)];
		const ask = r.to_do.find((x) => x.kind === "answer");
		const need = r.to_do.filter((x) => x.kind === "document");
		if (ask || need.length) {
			const answer = h("textarea", {});
			const files = need.map((d) => [h("label", {}, d.document), h("input", { type: "file", accept: "image/*", "data-doc": d.document })]);
			const id = uid("WEBA");
			out.push(h("div", { class: "card" }, ask ? [h("strong", {}, t("The office asks")), h("p", {}, ask.question), field("Your answer", answer)] : null, files,
				h("button", { class: "btn main wide", onclick: (e) => act(e.target, box, async () => {
					const documents = [];
					for (const i of e.target.parentElement.querySelectorAll("input[type=file]")) { const p = await photoOf(i); if (p) documents.push({ name: i.dataset.doc, photo_b64: p }); }
					await api("answer_request", { name, answer: answer.value, documents, app_id: id });
					go("request", name);
				}) }, t("Send"))));
		}
		out.push(r.steps.map((s) => h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, s.step), tagOf(s.status)), s.remarks ? h("div", {}, s.remarks) : null)));
		show(out);
	} };

	// ------------------------------------------------------------ notices (WEB-04)
	VIEWS.notices = { async draw() {
		const n = await api("notices");
		S.unread = n.unread;
		show(h("h1", {}, t("Notices")), n.unread ? h("button", { class: "btn", onclick: (e) => act(e.target, null, async () => {
			for (const x of n.notices.filter((y) => !y.read)) await api("notice_read", { notice: x.id });
			go("notices");
		}) }, t("Mark all as read")) : null, n.notices.map((x) => h("div", { class: "card", style: x.read ? "" : "border-color:#93c5fd" },
			h("div", { class: "row" }, h("strong", {}, x.title), h("span", { class: "soft" }, when(x.at))), h("div", {}, x.text))),
			n.notices.length ? null : h("p", { class: "soft" }, t("Nothing here yet.")));
	} };

	// ------------------------------------------------------------ facility booking (WEB-04)
	VIEWS.bookings = { tab: "services", async draw() {
		const mine = house();
		const [fac, list] = await Promise.all([api("facilities", { house: mine.house }), api("bookings")]);
		const box = h("div");
		show(back("services"), h("h1", {}, t("Facility booking")), box, h("h2", {}, t("Facilities")), h("div", { class: "list" }, fac.facilities.map((f) => h("div", { class: "card", onclick: () => go("book", f) },
			h("div", { class: "row" }, h("strong", {}, f.name), h("span", { class: "soft" }, `${f.opens}–${f.closes}`)), f.description ? h("div", { class: "soft" }, f.description) : null,
			f.fee ? row(t("Fee"), money(f.fee)) : null, f.deposit ? row(t("Refundable deposit"), money(f.deposit)) : null))),
			fac.facilities.length ? null : h("p", { class: "soft" }, t("Nothing here yet.")),
			h("h2", {}, t("My bookings")), list.bookings.map((b) => h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, b.facility_name), tagOf(b.status)),
				row(t("Date"), `${day(b.date)} · ${iso(b.from + "–" + b.to)}`), b.fee ? row(t("Fee"), money(b.fee)) : null, b.deposit ? row(t("Refundable deposit"), money(b.deposit)) : null, b.reason ? h("div", { class: "soft" }, b.reason) : null,
				b.can_cancel ? h("div", { class: "btns" }, h("button", { class: "btn", onclick: (e) => { if (confirm(t("Cancel this booking?"))) act(e.target, box, async () => { await api("cancel_booking", { booking: b.id }); go("bookings"); }); } },
					t("Cancel booking"))) : null)), list.bookings.length ? null : h("p", { class: "soft" }, t("Nothing here yet.")));
	} };

	VIEWS.book = { tab: "services", async draw(f) {
		const mine = house();
		const box = h("div");
		const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
		const date = h("input", { type: "date", value: today, min: today });
		const grid = h("div", { class: "slots" });
		const guests = h("input", { inputmode: "numeric", value: "" });
		const purpose = h("input", { maxlength: 140 });
		const note = h("div");
		let picked = [];
		const id = uid("WEBB");
		const drawSlots = async () => {
			picked = [];
			grid.replaceChildren(h("div", { class: "soft" }, "…"));
			const d = await api("facility_slots", { house: mine.house, facility: f.id, date: date.value }).catch((e) => ({ open: false, reason: e.message, slots: [] }));
			note.replaceChildren(d.open ? "" : msg(d.reason, "warn"));
			grid.replaceChildren(...d.slots.map((s, i) => h("button", { type: "button", disabled: !s.free, "data-i": i, onclick: (e) => {
				// slots in a row only: a tap next to the chosen ones adds to them, any other tap starts again
				if (picked.includes(i)) picked = picked.filter((x) => x < i);
				else if (picked.length && picked.length < f.max_slots && i === Math.max(...picked) + 1) picked.push(i);
				else picked = [i];
				for (const b of grid.children) b.className = picked.includes(Number(b.dataset.i)) ? "on" : "";
				e.preventDefault();
			} }, s.from)));
			grid.dataset.slots = JSON.stringify(d.slots);
		};
		date.addEventListener("change", drawSlots);
		const send = h("button", { class: "btn main wide", type: "button", onclick: () => act(send, box, async () => {
			if (!picked.length) throw new Error(t("Choose slots in a row"));
			const slots = JSON.parse(grid.dataset.slots);
			await api("book_facility", { house: mine.house, facility: f.id, date: date.value, from_time: slots[Math.min(...picked)].from, slots: picked.length, guests: guests.value || 0,
				purpose: purpose.value, app_id: id, source: "Portal" });
			go("bookings");
		}) }, t("Book"));
		show(back("bookings"), h("h1", {}, f.name), box, h("div", { class: "card" }, f.fee ? row(t("Fee"), money(f.fee)) : null, f.deposit ? row(t("Refundable deposit"), money(f.deposit)) : null,
			f.needs_approval ? h("p", { class: "soft" }, t("The office approves each booking.")) : null, field("Date", date), note, h("label", {}, t("Choose slots in a row")), grid,
			field("Guests", guests), field("Purpose", purpose), send));
		drawSlots();
	} };

	// ------------------------------------------------------------ gate passes (WEB-04)
	VIEWS.gate = { tab: "services", async draw() {
		const mine = house();
		const [g, log, ask] = await Promise.all([api("gate_passes", { house: mine.house }), api("gate_log", { house: mine.house }), api("gate_questions")]);
		const box = h("div");
		const kind = h("select", {}, g.kinds.map((k) => h("option", { value: k }, t(k))));
		const name = h("input", { maxlength: 80 }), mobile = h("input", { inputmode: "tel", maxlength: 15 }), vehicle = h("input", { maxlength: 12 });
		const until = h("input", { type: "datetime-local" });
		const regular = h("input", { type: "checkbox" });
		const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => h("label", { class: "check" }, h("input", { type: "checkbox", value: d, checked: true }), h("span", {}, t(d))));
		const daysBox = h("div", { hidden: true, class: "btns" }, days);
		regular.addEventListener("change", () => { daysBox.hidden = !regular.checked; });
		const send = h("button", { class: "btn main wide", type: "submit" }, t("Make the pass"));
		const id = uid("WEBG");
		const form = h("form", { class: "card", onsubmit: (e) => { e.preventDefault(); act(send, box, async () => {
			const p = await api("new_gate_pass", { house: mine.house, kind: kind.value, name: name.value, mobile: mobile.value, vehicle: vehicle.value, valid_to: until.value ? until.value.replace("T", " ") + ":00" : undefined,
				recurring: regular.checked ? 1 : 0, days: regular.checked ? days.map((d) => d.firstChild).filter((c) => c.checked).map((c) => c.value) : undefined, app_id: id, source: "Portal" });
			go("pass", p);
		}); } }, h("strong", {}, t("New pass")), field("Visitor", kind), field("Visitor's name", name), field("Mobile number", mobile), field("Vehicle number", vehicle), field("Valid until", until),
			h("label", { class: "check" }, regular, h("span", {}, t("Comes regularly"))), daysBox, send);
		show(back("services"), h("h1", {}, t("Gate passes")), box, ask.questions.map(gateQuestion), form,
			h("div", { class: "list" }, g.passes.map((p) => h("div", { class: "card", onclick: () => go("pass", p) }, h("div", { class: "row" }, h("strong", {}, p.name), tagOf(p.status)),
				h("div", { class: "soft" }, `${t(p.kind)} · ${t("Valid until")} ${when(p.to)}`)))),
			h("h2", {}, t("Who came")), log.entries.map((x) => h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, x.name), h("span", { class: "soft" }, t(x.kind))),
				row(t("In"), when(x.in)), x.out ? row(t("Out"), when(x.out)) : null)), log.entries.length ? null : h("p", { class: "soft" }, t("Nothing here yet.")));
	} };

	VIEWS.pass = { tab: "services", async draw(p) {
		const box = h("div");
		const qr = p.status === "Active" ? await api("gate_pass_qr", { gate_pass: p.id }).catch(() => null) : null;
		show(back("gate"), h("h1", {}, p.name), box, h("div", { class: "card" }, h("div", { class: "row" }, h("span", {}, t(p.kind)), tagOf(p.status)),
			p.status === "Active" ? [h("div", { class: "soft", style: "text-align:center" }, t("Pass code")), h("div", { class: "code" }, p.code), qr ? h("img", { class: "qr", src: qr.image, alt: "QR" }) : null,
				h("p", { class: "soft", style: "text-align:center" }, t("Show this code or QR at the gate."))] : null,
			row(t("From"), when(p.from)), row(t("Valid until"), when(p.to)), p.recurring ? row(t("Days"), (p.days.length ? p.days : ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]).map(t).join(", ")) : null,
			p.vehicle ? row(t("Vehicle number"), ltr(p.vehicle)) : null,
			p.status === "Active" ? h("div", { class: "btns" }, h("button", { class: "btn", onclick: (e) => act(e.target, box, async () => { await api("cancel_gate_pass", { gate_pass: p.id }); go("gate"); }) }, t("Cancel pass"))) : null));
	} };

	// ------------------------------------------------------------ the bill assistant (WEB-02; FS-AI-02)
	VIEWS.assistant = { tab: "services", async draw() {
		const mine = house();
		const st = await api("bill_assistant", { house: mine.house });
		const chat = h("div", { class: "chat" });
		const left = h("p", { class: "soft" }, `${st.left_today} ${t("questions left today")}`);
		const q = h("textarea", { maxlength: st.question_max, placeholder: t("Type your question") });
		const send = h("button", { class: "btn main wide", type: "button", onclick: () => {
			const text = q.value.trim();
			if (!text) return;
			chat.append(h("div", { class: "q" }, text));
			q.value = "";
			act(send, null, async () => {
				try { const r = await api("ask_bill", { house: mine.house, question: text }); chat.append(h("div", { class: "a" }, r.answer)); left.textContent = `${r.left_today} ${t("questions left today")}`; }
				catch (e) { chat.append(h("div", { class: "a" }, e.message)); }
			});
		} }, t("Ask"));
		show(back("services"), h("h1", {}, t("Ask about your bills")), h("p", { class: "soft" }, t("The assistant answers only from your own bills. For a correction, ask the office.")), chat, q, send, left);
	} };

	// ------------------------------------------------------------ more: profile, the office, sign out (WEB-06)
	const signOutButton = () => h("button", { class: "btn wide", onclick: (e) => act(e.target, null, async () => { await api("sign_out").catch(() => {}); S.token = null; S.houses = null; save(); start(); }) }, t("Sign out"));
	VIEWS.more = { async draw() {
		const mine = house();
		const [p, c] = await Promise.all([api("profile"), mine ? api("contacts", { society: mine.society }).catch(() => null) : null]);
		const box = h("div");
		const name = h("input", { value: p.name || "", maxlength: 140 });
		show(h("h1", {}, t("Profile")), box, h("div", { class: "card" }, field("Your name", name), row(t("Mobile number"), ltr(p.mobile || "")),
			h("button", { class: "btn main wide", onclick: (e) => act(e.target, box, async () => { await api("update_profile", { full_name: name.value }); box.replaceChildren(msg(t("Saved."), "ok")); }) }, t("Save"))),
			h("div", { class: "card" }, p.houses.map((x) => h("div", { class: "row" }, h("span", {}, `${t("House")} ${houseName(x)} · ${x.society_name}`), tagOf(x.status))),
				h("button", { class: "btn wide", onclick: () => signIn(true, true) }, t("Add another house"))),
			c && (c.address || c.office_hours || c.phone || c.email || (c.emergency || []).length) ? h("div", { class: "card" }, h("strong", {}, t("Office")), c.address ? h("div", {}, c.address) : null, c.office_hours ? h("div", { class: "soft" }, c.office_hours) : null,
				c.phone ? row(t("Phone"), h("a", { href: "tel:" + c.phone }, ltr(c.phone))) : null, c.email ? row("Email", h("a", { href: "mailto:" + c.email }, c.email)) : null,
				(c.emergency || []).map((x) => row(`${t("Emergency")}: ${x.department}`, h("a", { href: "tel:" + x.phone }, ltr(x.phone))))) : null,
			signOutButton(), foot());
	} };

	// ------------------------------------------------------------ start
	async function start() {
		setLang();
		if (!S.token) {
			api("society_info", { device_id: S.device }).then((r) => { if (r.societies.length === 1) brand(r.societies[0]); }).catch(() => {});
			return signIn();
		}
		go("home");
	}
	start();
})();
