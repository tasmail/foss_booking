"""Shared helpers of the integration scripts: connect to a site, build the fixtures, count rows, run workers.

These scripts need a bench with the app installed on a throw-away site; they are NOT part of the pytest unit tier.
Run them as described in AGENTS.md. Everything they create is named with the prefix `ZZ` and removed by `teardown`.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import frappe

PREFIX = "ZZ"
UTC = timezone.utc
ZONE = "Europe/Kyiv"
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")


def connect(site, sites_path):
	frappe.init(site=site, sites_path=sites_path)
	frappe.connect()
	frappe.set_user("Administrator")


def iso(instant):
	return instant.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_slot(week, hour, minute=0, weekday=0, zone=ZONE):
	"""The aware UTC instant of `hour:minute` local time on a working day: the `weekday` (0 = Monday) of the week
	`week` counted from the first Monday that is at least three days away (a negative week is in the past). Every
	scenario uses its own week, so the scenarios never share a time."""
	from foss_booking.engine.tz import first_instant, load_zone

	base = (datetime.now(UTC) + timedelta(days=3)).date()
	monday = base + timedelta(days=(-base.weekday()) % 7)
	day = monday + timedelta(days=7 * week + weekday)
	return first_instant(load_zone(zone), datetime(day.year, day.month, day.day, hour, minute))


def booker(tag, **extra):
	return {
		"name": f"{PREFIX} {tag}",
		"email": f"{PREFIX.lower()}-{tag}@example.com",
		"language": "en",
		**extra,
	}


# --- fixtures ----------------------------------------------------------------------------------------------------


RENTAL_ITEM = "ZZ-RENT-"  # the code prefix of the throw-away Items of rental offers (removed by `teardown`)


def rental_item(title):
	"""A non-stock Item for a rental offer of a scenario (a rental offer needs one); made once per title."""
	code = (RENTAL_ITEM + title.removeprefix(PREFIX).strip().upper().replace(" ", "-"))[:140]
	if not frappe.db.exists("Item", code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": "All Item Groups",
				"stock_uom": "Nos"
				if frappe.db.exists("UOM", "Nos")
				else frappe.db.get_value("UOM", {}, "name"),
				"is_stock_item": 0,
			}
		).insert(ignore_permissions=True)
	return code


def insert(doctype, **values):
	if doctype == "Booking Offer" and values.get("booking_mode") == "Rental" and not values.get("item"):
		values["item"] = rental_item(values["title"])
	doc = frappe.get_doc({"doctype": doctype, **values})
	doc.insert(ignore_permissions=True)
	return doc


def set_settings(**values):
	for key, value in values.items():
		frappe.db.set_single_value("Booking Settings", key, value)
	frappe.db.commit()
	frappe.clear_cache(doctype="Booking Settings")


def make_fixtures():
	"""Resources Anna, Boris, Clara (one seat), Room (two seats), a night resource, and the services used by the
	scenarios. Returns a dict of names."""
	set_settings(
		business_time_zone=ZONE,
		confirm_by_email=0,
		max_bookings_per_email_per_day=0,
		max_open_bookings_per_email=0,
		email_confirmation_hold_minutes=15,
		create_lead=0,
		contact_email="",
		notify_resource=1,
		max_mails_per_recipient_per_day=0,
		mail_body_retention_days=30,
		enabled=1,
	)
	week = insert(
		"Booking Availability Schedule",
		title=f"{PREFIX} Weekdays",
		time_zone=ZONE,
		weekly=[{"weekday": d, "from_time": "09:00:00", "to_time": "17:00:00"} for d in WEEKDAYS],
	)
	night = insert(
		"Booking Availability Schedule",
		title=f"{PREFIX} Night",
		time_zone=ZONE,
		overrides=[
			{"date": "2026-10-25", "from_time": "02:00:00", "to_time": "06:00:00"},
			{"date": "2027-03-28", "from_time": "02:00:00", "to_time": "06:00:00"},
		],
	)
	names = {"week": week.name, "night": night.name}
	for key, capacity, schedule in (
		("anna", 1, week),
		("boris", 1, week),
		("clara", 1, week),
		("room", 2, week),
		("night_spec", 1, night),
	):
		names[key] = insert(
			"Booking Resource", title=f"{PREFIX} {key}", schedule=schedule.name, capacity=capacity
		).name

	def service(key, members, **extra):
		values = {
			"title": f"{PREFIX} {key}",
			"is_published": 1,
			"duration_minutes": 30,
			"slot_step_minutes": 30,
			"buffer_before": 0,
			"buffer_after": 0,
			"min_notice_minutes": 0,
			"horizon_days": 100,  # week 12 of the scenarios is up to 92 days away, whatever weekday today is
			"daily_limit": 0,
			"cancel_cutoff_hours": 0,
			"reschedule_cutoff_hours": 0,
			"resources": [{"resource": names[m]} for m in members],
			**extra,
		}
		names[key] = insert("Booking Offer", **values).name

	service("single", ["anna", "boris", "clara"])
	service("rr", ["anna", "boris"], assignment="Round robin")
	service("team", ["anna", "boris"], assignment="Collective")
	service("seats", ["room"])
	service("approval", ["clara"], confirm_mode="Owner approves")
	service("night", ["night_spec"], horizon_days=0)
	service("buffered", ["clara"], buffer_before=10, buffer_after=15, duration_minutes=30)
	frappe.db.commit()
	return names


def teardown(since):
	"""Remove everything the scripts created since the system time `since`, in the order that leaves no link behind."""
	frappe.set_user("Administrator")
	frappe.db.rollback()
	events = frappe.get_all("Event", filters={"reference_doctype": "Booking"}, pluck="name")
	for event in events:
		frappe.db.sql("delete from `tabEvent Participants` where parent = %s", event)
		frappe.db.sql("delete from `tabEvent` where name = %s", event)
	frappe.db.sql("delete from `tabBooking Reminder Log`")
	queue = frappe.db.sql_list(
		"select name from `tabEmail Queue` where creation >= %s and (reference_doctype = 'Booking' "
		"or (reference_doctype = 'Note' and reference_name like %s))",
		(since, f"{PREFIX}%"),
	)
	if queue:
		frappe.db.delete("Email Queue Recipient", {"parent": ["in", queue]})
		frappe.db.delete("Email Queue", {"name": ["in", queue]})
	frappe.db.sql("delete from `tabBooking Slot Cell`")
	frappe.db.sql("delete from `tabBooking Resource Row`")
	frappe.db.sql("delete from `tabBooking Answer`")
	frappe.db.sql("delete from `tabBooking`")
	frappe.db.sql("delete from `tabVersion` where ref_doctype like 'Booking%'")
	for doctype in ("Booking Offer", "Booking Resource", "Booking Availability Schedule"):
		for name in frappe.get_all(doctype, pluck="name"):
			if frappe.db.get_value(doctype, name, "title").startswith(PREFIX):
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	for code in frappe.get_all("Item", filters={"name": ["like", f"{RENTAL_ITEM}%"]}, pluck="name"):
		frappe.delete_doc("Item", code, force=True, ignore_permissions=True)
	for doctype, field in (("Lead", "email_id"), ("Contact", "email_id")):
		for name in frappe.get_all(doctype, filters={field: ["like", f"{PREFIX.lower()}-%"]}, pluck="name"):
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	for name in frappe.get_all("Customer", filters={"customer_name": ["like", f"{PREFIX}%"]}, pluck="name"):
		frappe.delete_doc("Customer", name, force=True, ignore_permissions=True)
	for name in frappe.get_all("User", filters={"email": ["like", f"{PREFIX.lower()}-%"]}, pluck="name"):
		frappe.delete_doc("User", name, force=True, ignore_permissions=True)
	frappe.db.sql("delete from `tabError Log` where reference_doctype = 'Booking' and creation >= %s", since)
	frappe.db.sql(
		"delete from `tabComment` where reference_doctype = 'Event' and comment_type = 'Deleted' and creation >= %s",
		since,
	)
	frappe.db.sql(
		"delete from `tabDeleted Document` where creation >= %s and deleted_doctype in "
		"('Booking Offer', 'Booking Resource', 'Booking Availability Schedule', 'Event', 'Customer', "
		"'Lead', 'Contact', 'User')",
		since,
	)
	frappe.db.commit()


# --- counting ----------------------------------------------------------------------------------------------------


def count(doctype, **filters):
	return frappe.db.count(doctype, filters)


def cells_of(booking):
	return frappe.db.sql_list("select cell_start_utc from `tabBooking Slot Cell` where booking = %s", booking)


def orphan_cells():
	"""Cells whose Booking does not exist, and bookings that should hold cells but hold none."""
	orphans = frappe.db.sql(
		"select count(*) from `tabBooking Slot Cell` c left join `tabBooking` b on b.name = c.booking "
		"where b.name is null"
	)[0][0]
	holding = ", ".join(f"'{s}'" for s in ("Pending confirmation", "Pending payment", "Confirmed"))
	empty = frappe.db.sql(
		f"select count(*) from `tabBooking` b where b.status in ({holding}) "
		"and not exists (select 1 from `tabBooking Slot Cell` c where c.booking = b.name)"
	)[0][0]
	return orphans, empty


def expected_cells(booking):
	from foss_booking.booking_core import logic, service

	doc = frappe.get_doc("Booking", booking)
	people = service.participants(booking)
	return len(logic.cell_rows(people, doc.blocked_start_utc, doc.blocked_end_utc))


# --- workers -----------------------------------------------------------------------------------------------------


def worker_main(index, site, sites_path, barrier, jobs, queue):
	"""One OS process: its own connection as Guest; for each job wait at the barrier, then act at once."""
	connect(site, sites_path)
	frappe.set_user("Guest")
	from foss_booking.booking_core import service
	from foss_booking.booking_core.errors import BookingError

	for job in jobs:
		barrier.wait(timeout=180)
		started = time.time()
		try:
			if job["kind"] == "book":
				target = job["targets"][index % len(job["targets"])]
				start = job["start"]
				if job.get("spread"):  # every worker asks for its own time, `spread` minutes apart
					start = iso(
						datetime.fromisoformat(start.replace("Z", "+00:00"))
						+ timedelta(minutes=job["spread"][index])
					)
				result = service.book(
					target["offer"],
					start,
					booker(job.get("email") or f"w{index}r{job['id']}"),
					resource=target.get("resource"),
				)
				outcome = {"ok": True, "name": result["name"]}
			else:
				result = service.reschedule_booking(job["booking"][index], job["start"], by="Staff")
				outcome = {"ok": True, "name": result["name"]}
		except BookingError as error:
			outcome = {"ok": False, "status": error.http_status, "kind": type(error).__name__}
		except Exception as error:  # noqa: BLE001 - reported to the parent as a failure
			outcome = {"ok": False, "status": 500, "kind": repr(error)[:200]}
		queue.put((index, job["id"], outcome, round(time.time() - started, 3)))
	frappe.destroy()


def run_workers(site, sites_path, n, jobs):
	"""Start `n` processes; every job is run by all of them at the same moment. Returns `{job id: [outcome]}`."""
	import multiprocessing

	ctx = multiprocessing.get_context("spawn")
	barrier, queue = ctx.Barrier(n), ctx.Queue()
	processes = [
		ctx.Process(target=worker_main, args=(i, site, sites_path, barrier, jobs, queue)) for i in range(n)
	]
	for process in processes:
		process.start()
	results = {}
	for _ in range(n * len(jobs)):
		index, job_id, outcome, seconds = queue.get(timeout=300)
		results.setdefault(job_id, []).append({**outcome, "worker": index, "seconds": seconds})
	for process in processes:
		process.join(timeout=60)
	frappe.db.rollback()  # end this connection's snapshot, so it sees what the workers committed
	return results


class Report:
	def __init__(self):
		self.lines, self.failed, self.not_run = [], 0, 0

	def skip(self, name, reason):
		"""Checks that could not be made on this site: neither a pass nor a failure (counted apart in the summary)."""
		self.lines.append(f"NOT RUN {name}: {reason}")
		print(self.lines[-1], flush=True)
		self.not_run += 1

	def check(self, name, ok, detail=""):
		self.lines.append(f"{'PASS' if ok else 'FAIL'} {name}{': ' + str(detail) if detail != '' else ''}")
		print(self.lines[-1], flush=True)
		if not ok:
			self.failed += 1
		return ok

	def raises(self, name, kind, function, *args, **kwargs):
		"""The call must raise `kind`; returns the exception."""
		try:
			function(*args, **kwargs)
		except kind as error:
			self.check(name, True, type(error).__name__)
			return error
		except Exception as error:  # noqa: BLE001
			self.check(name, False, f"raised {error!r}")
			return error
		self.check(name, False, "did not raise")
		return None


def dump(value):
	return json.dumps(value, default=str, sort_keys=True)


def hold_lock(site, sites_path, resource, cell, seconds, ready):
	"""A second connection that inserts ONE cell row and keeps its transaction open for `seconds`, then rolls back:
	whoever inserts the same key waits on this lock."""
	connect(site, sites_path)
	stamp = "2000-01-01 00:00:00"
	frappe.db.sql(
		"insert into `tabBooking Slot Cell` (name, creation, modified, modified_by, owner, docstatus, idx, "
		"resource, cell_start_utc, seat, booking) values (%s, %s, %s, 'Administrator', 'Administrator', "
		"0, 0, %s, %s, 1, 'HELD')",
		(f"{PREFIX}-held", stamp, stamp, resource, cell),
	)
	ready.set()
	time.sleep(seconds)
	frappe.db.rollback()
	frappe.destroy()


# --- mail --------------------------------------------------------------------------------------------------------


def read_mails(booking):
	"""The Email Queue rows of a booking, oldest first, parsed: `{"to", "subject", "plain", "html", "ics_text",
	"ics" (an IcsEvent or None), "reply_to", "headers", "text" (every decoded part together), "status"}`."""
	import email
	from email import policy

	from foss_booking.engine.ics import parse_ics

	rows = frappe.get_all(
		"Email Queue",
		filters={"reference_doctype": "Booking", "reference_name": booking},
		fields=["name", "message", "status"],
		order_by="creation asc, name asc",
	)
	out = []
	for row in rows:
		msg = email.message_from_string(row.message, policy=policy.SMTP)
		plain, html = msg.get_body(("plain",)), msg.get_body(("html",))
		cal = next((part for part in msg.walk() if part.get_content_type() == "text/calendar"), None)
		ics_text = cal.get_content() if cal else ""
		item = {
			"name": row.name,
			"status": row.status,
			"to": sorted(
				frappe.get_all("Email Queue Recipient", filters={"parent": row.name}, pluck="recipient")
			),
			"subject": str(msg["Subject"]),
			"reply_to": str(msg["Reply-To"] or ""),
			"plain": plain.get_content() if plain else "",
			"html": html.get_content() if html else "",
			"ics_text": ics_text,
			"ics": parse_ics(ics_text) if ics_text else None,
			"headers": [key.lower() for key in msg],
			"calendar_header": cal["Content-Type"] if cal else "",
			"disposition": cal["Content-Disposition"] if cal else "",
		}
		item["text"] = item["plain"] + item["html"] + ics_text
		out.append(item)
	return out


def summary(mail):
	"""The booking summary of a parsed mail (`read_mails`) as `{label: value}`, read from the HTML table of the
	template (the text part is Frappe's conversion of the HTML)."""
	import re
	from html import unescape

	cells = re.findall(
		r"<td[^>]*>([^<]*)</td>\s*<td[^>]*>\s*<strong[^>]*>(.*?)</strong>", mail["html"], re.DOTALL
	)
	return {
		unescape(label).strip(): unescape(re.sub(r"<[^>]+>", "", value)).strip() for label, value in cells
	}


def queue_count():
	return frappe.db.count("Email Queue")


def reminder_worker(index, site, sites_path, barrier, now, queue):
	"""One OS process of the reminder scenario: wait at the barrier, run `send_reminders(now)` at once."""
	connect(site, sites_path)
	from foss_booking.notify.reminders import send_reminders

	barrier.wait(timeout=180)
	try:
		queue.put((index, send_reminders(now=datetime.fromisoformat(now)), None))
	except Exception as error:  # noqa: BLE001 - reported to the parent
		queue.put((index, None, repr(error)[:300]))
	frappe.destroy()


def run_reminder_workers(site, sites_path, n, now):
	"""`n` processes call `send_reminders(now)` at the same moment; returns `[(index, queued, error)]`."""
	import multiprocessing

	ctx = multiprocessing.get_context("spawn")
	barrier, queue = ctx.Barrier(n), ctx.Queue()
	processes = [
		ctx.Process(target=reminder_worker, args=(i, site, sites_path, barrier, now.isoformat(), queue))
		for i in range(n)
	]
	for process in processes:
		process.start()
	results = [queue.get(timeout=300) for _ in range(n)]
	for process in processes:
		process.join(timeout=60)
	frappe.db.rollback()
	return results
