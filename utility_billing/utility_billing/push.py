# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""Push notifications to phones through Google's push service (free; Android and iPhone) (increment 91).

The key is SoftVerx's push project's service account, kept outside the code and the project folder: the site configuration's
`ums_push_service_account` holds the path of its JSON file (or the JSON itself). Without it nothing is pushed and each notice
says "Not set up"; the notices still reach the app's notice list. The service account signs a short token (RS256) that is
exchanged for an access token, kept for 50 minutes.
"""

import json
import time

import frappe

SENT, GONE, FAILED, NOT_SET_UP = "Sent", "Gone", "Failed", "Not set up"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
# v1.4.4 (user: "Yes, v1.4.4"): the resident app's own Android notification channel; without it Android used a fallback channel
ANDROID_CHANNEL = "default"


def service_account() -> dict | None:
	value = frappe.conf.get("ums_push_service_account")
	if not value:
		return None
	if isinstance(value, dict):
		data = value
	else:
		text = str(value).strip()
		if not text.startswith("{"):
			try:
				with open(text, encoding="utf-8") as fh:
					text = fh.read()
			except OSError:
				return None
		try:
			data = json.loads(text)
		except ValueError:
			return None
	return data if all(data.get(k) for k in ("project_id", "client_email", "private_key")) else None


def access_token(sa) -> str:
	key = f"ub_push_token:{sa['client_email']}"
	cached = frappe.cache.get_value(key)
	if cached:
		return cached
	import jwt  # noqa: PLC0415
	import requests  # noqa: PLC0415

	now = int(time.time())
	assertion = jwt.encode({"iss": sa["client_email"], "scope": SCOPE, "aud": TOKEN_URL, "iat": now, "exp": now + 3600}, sa["private_key"], algorithm="RS256")
	r = requests.post(TOKEN_URL, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion}, timeout=15)
	r.raise_for_status()
	token = r.json()["access_token"]
	frappe.cache.set_value(key, token, expires_in_sec=50 * 60)
	return token


def send(push_token, title, body, data=None) -> tuple[str, str | None]:
	"""(status, detail): Sent, Gone (the app is no longer on that phone), Failed or Not set up."""
	sa = service_account()
	if not sa:
		return NOT_SET_UP, "No push key on this server"
	import requests  # noqa: PLC0415

	try:
		message = {"token": push_token, "notification": {"title": title, "body": body},
		           "data": {k: str(v) for k, v in (data or {}).items()}, "android": {"priority": "high", "notification": {"channel_id": ANDROID_CHANNEL}},
		           "apns": {"payload": {"aps": {"sound": "default"}}}}
		r = requests.post(SEND_URL.format(project=sa["project_id"]), json={"message": message},
		                  headers={"Authorization": f"Bearer {access_token(sa)}"}, timeout=15)
	except Exception as e:  # noqa: BLE001  a push service problem must never stop the notice
		return FAILED, str(e)[:140]
	if r.status_code == 200:
		return SENT, r.json().get("name")
	if r.status_code == 404 or "UNREGISTERED" in r.text:
		return GONE, "The app is no longer on this phone"
	return FAILED, f"{r.status_code}: {r.text[:120]}"
