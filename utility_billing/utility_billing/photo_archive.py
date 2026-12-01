# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""The meter photographs of a closed reading cycle, archived to the society's office computer (increment 75).

User, 2026-12-01: "meter snaps can be retained for a couple of months depending upon the storage of the phone but we can import
them on hard disk of the office computers of the society, check which is the best practice, and make the things configurable".

The practice chosen (UAMRP docs/requirements-test-report.md, D2): the server is the record, not the phone; the office disk keeps an
archive *of the server*, made per closed cycle, never by copying phones; photos leave the server only after the archive is saved
and only when the society says how long to keep them.

1. Archive Photographs (a closed cycle): one ZIP, Society / Month / Route / <meter>_<date>_<kind>.jpg, with index.csv (account,
   meter, reading, reader, time, SHA-256 and whether the file still matches the fingerprint the phone sent) and a README. The ZIP's
   own SHA-256 is kept on the cycle, so the copy on the office disk can be checked later.
2. Archive Saved: someone in the office confirms the ZIP is on the office computer and a second copy is kept.
3. Every day: a saved archive's ZIP leaves the server after 7 days (it is a copy), and once the cycle is older than
   *Keep Photos on the Server (months)* (Phone App Settings; 0 keeps them) its photos are removed. Each photo's fingerprint and its
   place in the archive stay on its record; bills already issued are unchanged, a reprint shows no photo.
"""

import csv
import hashlib
import io
import os
import re
import zipfile

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, cstr, get_datetime, getdate, now_datetime, nowdate

ZIP_KEEP_DAYS = 7
INDEX = ["archive_path", "kind", "register", "reference_no", "consumer", "meter", "reading", "reading_date", "present_reading",
         "export_reading", "mdi_kw", "reader", "taken_at", "phone_session", "source", "sha256", "check"]


def _safe(text) -> str:
	return re.sub(r"[^A-Za-z0-9._-]+", "-", cstr(text)).strip("-") or "x"


def _path_of(file_url: str) -> str | None:
	name = frappe.db.get_value("File", {"file_url": file_url}, "name")
	if not name:
		return None
	path = frappe.get_doc("File", name).get_full_path()
	return path if path and os.path.exists(path) else None


def _sha(path: str) -> str:
	h = hashlib.sha256()
	with open(path, "rb") as f:
		for block in iter(lambda: f.read(1 << 20), b""):
			h.update(block)
	return h.hexdigest()


def _office(cycle: str):
	frappe.has_permission("Reading Cycle", "write", cycle, throw=True)  # the office's work: a reader may read a cycle, not this
	c = frappe.get_doc("Reading Cycle", cycle)
	if c.status != "Closed":
		frappe.throw(_("Close the reading cycle first: its photographs are archived once its readings are final."))
	return c


def photos_of(cycle: str) -> list[dict]:
	"""Every photograph of the cycle: each phone session's (applied or superseded, every kind), and a reading's own photo when it
	didn't come from a phone (typed in the office with a photo attached)."""
	readings = {r.name: r for r in frappe.get_all("Meter Reading", filters={"reading_cycle": cycle}, fields=[
		"name", "connection", "consumer_name", "meter", "route", "reading_date", "present_reading", "present_export_reading", "mdi_kw",
		"photo", "export_photo", "assigned_reader", "source"])}
	out, seen = [], set()
	if readings:
		rows = frappe.db.sql("""select p.name row, p.kind, p.register_id, p.photo, p.sha256, p.taken_at, s.name session, s.meter_reading,
		                               s.reader
		                        from `tabPhone Reading Photo` p join `tabPhone Reading Session` s on s.name = p.parent
		                        where p.parenttype = 'Phone Reading Session' and s.meter_reading in %s and ifnull(p.photo, '') != ''
		                        order by s.meter_reading, p.taken_at, p.idx""", (list(readings),), as_dict=True)
		for p in rows:
			out.append({**p, "reading": readings[p.meter_reading], "source": "Phone"})
			seen.add(p.photo)
	checks = {r.name: r for r in frappe.get_all("Check Meter Reading", filters={"reading_cycle": cycle}, fields=[
		"name", "measures as consumer_name", "meter", "route", "reading_date", "present_reading", "mdi_kw", "photo", "assigned_reader", "source"])}
	if checks:
		for c in checks.values():
			c.update({"connection": c.consumer_name, "present_export_reading": None, "export_photo": None})
		for p in frappe.db.sql("""select p.name row, p.kind, p.register_id, p.photo, p.sha256, p.taken_at, s.name session,
		                                 s.check_meter_reading meter_reading, s.reader
		                          from `tabPhone Reading Photo` p join `tabPhone Reading Session` s on s.name = p.parent
		                          where p.parenttype = 'Phone Reading Session' and s.check_meter_reading in %s and ifnull(p.photo, '') != ''
		                          order by s.check_meter_reading, p.taken_at, p.idx""", (list(checks),), as_dict=True):
			out.append({**p, "reading": checks[p.meter_reading], "source": "Phone (transformer meter)"})
			seen.add(p.photo)
	for r in readings.values():
		for field, kind in (("photo", "Display"), ("export_photo", "Export")):
			url = r.get(field)
			if url and url not in seen:
				out.append({"row": None, "kind": kind, "register_id": None, "photo": url, "sha256": None, "taken_at": r.reading_date,
				            "session": None, "meter_reading": r.name, "reader": r.assigned_reader, "reading": r, "source": "Office"})
				seen.add(url)
	return out


@frappe.whitelist(methods=["POST"])
def build(cycle: str) -> dict:
	"""Archive Photographs: the cycle's photographs in one ZIP for the office computer. Runs in the background (progress.JOBS)."""
	from utility_billing.utility_billing import progress  # noqa: PLC0415

	c = _office(cycle)
	if c.get("archive_status") == "Photos Removed":
		frappe.throw(_("This cycle's photographs were already removed from the server; its archive is on the office computer."))
	photos = photos_of(cycle)
	month = getdate(c.billing_month).strftime("%Y-%m")
	top = f"{_safe(c.society)}/{month}"
	name = f"photos-{_safe(c.name)}-{now_datetime().strftime('%Y%m%d-%H%M%S')}.zip"
	target = frappe.get_site_path("private", "files", name)
	problems, used = 0, set()
	index = io.StringIO()
	w = csv.writer(index)
	w.writerow(INDEX)
	with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as z:  # photos are JPEGs already
		for i, p in enumerate(photos, 1):
			if i % 50 == 0:
				progress.step(_("Photographs: {0} of {1}").format(i, len(photos)), i, len(photos))
			r = p["reading"]
			path = _path_of(p["photo"])
			actual = _sha(path) if path else None
			check = "MISSING" if not path else ("OK" if not p["sha256"] or p["sha256"] == actual else "DIFFERS")
			if check != "OK":
				problems += 1
			ext = os.path.splitext(p["photo"])[1].lower() or ".jpg"
			base = "_".join(x for x in (_safe(r.meter), str(r.reading_date or ""), _safe(p["kind"]), _safe(p["register_id"]) if p["register_id"] else "",
			                            (actual or p["sha256"] or "nofile")[:8]) if x)
			arc = f"{top}/{_safe(r.route or 'no-route')}/{base}{ext}"
			while arc in used:
				arc = arc[: -len(ext)] + "_" + ext
			used.add(arc)
			if path:
				z.write(path, arc)
			w.writerow([arc if path else "", p["kind"], p["register_id"] or "", r.connection, r.consumer_name or "", r.meter or "", r.name,
			            r.reading_date or "", r.present_reading, r.present_export_reading, r.mdi_kw, p["reader"] or "", p["taken_at"] or "",
			            p["session"] or "", p["source"], actual or p["sha256"] or "", check])
		z.writestr(f"{top}/index.csv", index.getvalue())
		z.writestr(f"{top}/README.txt", _readme(c, len(photos), problems))
	# a transaction rolled back (a failure, or a test) takes its archive file with it
	frappe.db.after_rollback.add(lambda: os.path.exists(target) and os.remove(target))
	zsha = _sha(target)
	f = frappe.get_doc({"doctype": "File", "file_name": name, "file_url": f"/private/files/{name}", "is_private": 1,
	                    "attached_to_doctype": "Reading Cycle", "attached_to_name": c.name})
	f.flags.copy_from_existing_file = True  # the ZIP is already in place: register it, don't copy it (a second copy was left, 2026-12-01)
	f.insert(ignore_permissions=True)
	old = c.get("archive_file")
	frappe.db.set_value("Reading Cycle", c.name, {
		"archive_status": "Built", "archive_file": f.file_url, "archive_built_on": now_datetime(), "archive_photos": len(photos),
		"archive_problems": problems, "archive_sha256": zsha, "archive_saved_by": None, "archive_saved_on": None}, update_modified=False)
	if old and old != f.file_url:
		_delete_files(old)  # an earlier archive of the same cycle: the new one replaces it
	return {"photos": len(photos), "problems": problems, "file_url": f.file_url, "sha256": zsha, "size_mb": round(os.path.getsize(target) / 1048576, 1)}


def _readme(c, n, problems) -> str:
	return "\n".join([
		f"Meter photographs of reading cycle {c.name} ({c.society}, {getdate(c.billing_month).strftime('%B %Y')}).",
		f"Archived {now_datetime().strftime('%Y-%m-%d %H:%M')} from the Utility Management System: {n} photographs, {problems} missing or changed.",
		"",
		"Folders: route, then one file per photograph: <meter>_<reading date>_<kind>[_<register>]_<first 8 of its SHA-256>.",
		"index.csv lists every photograph with its account, meter, reading, reader and time, and its SHA-256 fingerprint:",
		"a file whose fingerprint still matches has not been altered since the phone sent it (check: OK).",
		"",
		"Keep this archive on the office computer and a second copy elsewhere (another disk or a cloud folder): one disk is not a backup.",
	]) + "\n"


@frappe.whitelist(methods=["POST"])
def mark_saved(cycle: str) -> dict:
	"""Archive Saved: the office confirms the archive is on the office computer and a second copy is kept. Only then may the
	server's photographs be removed, when the cycle is old enough."""
	c = _office(cycle)
	if c.get("archive_status") != "Built":
		frappe.throw(_("Archive the photographs first, then confirm the archive is saved."))
	frappe.db.set_value("Reading Cycle", c.name, {"archive_status": "Saved", "archive_saved_by": frappe.session.user,
	                                              "archive_saved_on": now_datetime()}, update_modified=False)
	return {"status": "Saved", "remove_after": str(removal_date(c)) if removal_date(c) else None}


def removal_date(c):
	"""The day the server's photographs of a saved cycle go, or None when the society keeps them."""
	from utility_billing.api.field_v1 import settings  # noqa: PLC0415

	months = settings().server_photo_months
	return add_months(getdate(c.billing_month), months + 1) if months > 0 else None  # counted from the end of the billing month


def _delete_files(file_url: str):
	"""The file's records, and the file on disk once no record points at it. A file registered as it stood (the archive ZIP)
	has no content hash, and the file manager then leaves the disk file behind (found 2026-12-01)."""
	path = None
	for name in frappe.get_all("File", filters={"file_url": file_url}, pluck="name"):
		doc = frappe.get_doc("File", name)
		path = path or doc.get_full_path()
		frappe.delete_doc("File", name, ignore_permissions=True, force=True)
	if path and os.path.exists(path) and not frappe.db.exists("File", {"file_url": file_url}):
		os.remove(path)


def remove_photos(cycle: str) -> int:
	"""The saved cycle's photographs leave the server. Each record keeps the photo's fingerprint and where the archive has it."""
	c = frappe.get_doc("Reading Cycle", cycle)
	if c.get("archive_status") != "Saved":
		frappe.throw(_("Only photographs of a cycle whose archive is saved on the office computer can be removed."))
	n = 0
	for p in photos_of(cycle):
		_delete_files(p["photo"])
		if p["row"]:
			frappe.db.set_value("Phone Reading Photo", p["row"], "photo", None, update_modified=False)
		n += 1
	for r in frappe.get_all("Meter Reading", filters={"reading_cycle": cycle}, pluck="name"):
		frappe.db.set_value("Meter Reading", r, {"photo": None, "export_photo": None}, update_modified=False)
	for r in frappe.get_all("Check Meter Reading", filters={"reading_cycle": cycle}, pluck="name"):
		frappe.db.set_value("Check Meter Reading", r, "photo", None, update_modified=False)
	frappe.db.set_value("Reading Cycle", cycle, {"archive_status": "Photos Removed", "photos_removed_on": now_datetime()}, update_modified=False)
	return n


def daily():
	"""Scheduler: a saved archive's ZIP leaves the server after a week; a saved cycle's photographs after the society's months."""
	for c in frappe.get_all("Reading Cycle", filters={"archive_status": "Saved"},
	                        fields=["name", "billing_month", "archive_file", "archive_saved_on", "archive_problems"]):
		frappe.db.savepoint("photo_archive")  # one cycle at a time: a failure doesn't undo the others
		try:
			if c.archive_file and c.archive_saved_on and get_datetime(c.archive_saved_on) < get_datetime(add_days(nowdate(), -ZIP_KEEP_DAYS)):
				_delete_files(c.archive_file)
				frappe.db.set_value("Reading Cycle", c.name, "archive_file", None, update_modified=False)
			due = removal_date(c)
			if due and getdate(nowdate()) >= due and not cint(c.archive_problems):
				remove_photos(c.name)
		except Exception:
			frappe.db.rollback(save_point="photo_archive")
			frappe.log_error(title=f"Photo archive: {c.name}")
		if not frappe.flags.in_test:  # in tests the test's own transaction is kept whole
			frappe.db.commit()
